<script setup lang="ts">
/**
 * SYS-14 续费中心
 *
 * 账号有效期到期后，除白名单接口（`/billing`、`/auth`、`/notifications`、`/meta`、
 * `/health`）外所有业务接口都会被 `40201` 拦截。本页是唯一的「自救」入口：
 *
 * 1. `GET  /billing/account` 读当前状态（剩余天数 / 是否已到期）；
 * 2. `GET  /billing/plans` 列在售套餐；
 * 3. `POST /billing/preview` 预览「买这个套餐后到期日到哪天、要付多少」；
 * 4. `POST /billing/orders` 下单（`clientUuid` 幂等，重复点击不会生成多张单）；
 * 5. `POST /billing/orders/{no}/pay` 取渠道参数，演示环境走 `/mock-pay` 直接入账。
 *
 * 这条链路没有演示数据兜底：金额相关接口不可达时直接报错，绝不静默成功。
 */
import { computed, onMounted, ref } from 'vue'

import AppPagination from '@/components/ui/AppPagination.vue'
import AppTable from '@/components/ui/AppTable.vue'
import AppTag from '@/components/ui/AppTag.vue'
import { useAppStore } from '@/app/store'
import {
  cancelOrder,
  createOrder,
  getAccount,
  listMyOrders,
  listPlans,
  mockPay,
  orderStatusLabel,
  payOrder,
  previewRenewal,
  yuan,
} from '@/services/billingApi'
import type { MyAccount, RenewQuote, SaaSOrder, SaaSPlan } from '@/services/billingApi'
import { EXPIRY_LABEL, EXPIRY_TONE, formatExpire, setAccountState } from '@/stores/account'
import type { StatusTone, TableColumn } from '@/types/ui'
import CfgAction from '@/modules/cfg/components/CfgAction.vue'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'
import '@/modules/cfg/cfg.css'
import '@/modules/sys/sys.css'

const store = useAppStore()

const account = ref<MyAccount | null>(null)
const plans = ref<SaaSPlan[]>([])
const orders = ref<SaaSOrder[]>([])
const orderTotal = ref(0)
const page = ref(1)
const pageSize = ref(10)

const loading = ref(true)
const loadError = ref('')

const selectedPlanId = ref<number | null>(null)
const quote = ref<RenewQuote | null>(null)
const quoteBusy = ref(false)
const paying = ref(false)
const busyOrderNo = ref('')

/** 幂等键：同一套餐反复点击只生成一张订单，换套餐后重新生成 */
const clientUuid = ref(newUuid())

function newUuid(): string {
  const cryptoObj = globalThis.crypto as Crypto | undefined
  if (cryptoObj && typeof cryptoObj.randomUUID === 'function') return cryptoObj.randomUUID()
  return `renew-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`
}

const accountState = computed(() => account.value?.state ?? 'NONE')
const expireState = computed(() => EXPIRY_LABEL[accountState.value])
const expireTone = computed<StatusTone>(() => EXPIRY_TONE[accountState.value])
const expireText = computed(() => formatExpire(account.value?.expireAt ?? null))
const daysText = computed(() => {
  const days = account.value?.daysLeft
  if (typeof days !== 'number') return '—'
  return days > 0 ? `${days} 天` : '已过期'
})
const blocked = computed(() => accountState.value === 'EXPIRED')

const selectedPlan = computed(
  () => plans.value.find((item) => item.id === selectedPlanId.value) ?? null,
)

const ORDER_TONE: Record<string, StatusTone> = {
  PENDING: 'warning',
  PAID: 'done',
  CANCELLED: 'idle',
  CLOSED: 'idle',
  REFUNDED: 'neutral',
}

const columns: TableColumn[] = [
  { key: 'orderNo', title: '订单号', primary: true, minWidth: 190 },
  { key: 'planName', title: '套餐', width: 150 },
  { key: 'amountCents', title: '金额', width: 110, align: 'right' },
  { key: 'status', title: '状态', width: 100 },
  { key: 'createdAt', title: '下单时间', width: 160 },
  { key: 'expireAtAfter', title: '续费后到期', width: 130 },
  { key: 'ops', title: '操作', width: 170, align: 'right' },
]

function orderTone(status: string): StatusTone {
  return ORDER_TONE[status] ?? 'neutral'
}

function shortTime(value: unknown): string {
  const text = String(value ?? '')
  if (!text) return '—'
  return text.replace('T', ' ').slice(0, 16)
}

async function selectPlan(id: number): Promise<void> {
  selectedPlanId.value = id
  clientUuid.value = newUuid()
  quoteBusy.value = true
  try {
    quote.value = await previewRenewal(id)
  } catch (err) {
    quote.value = null
    store.notify(errorMessage(err), 'error')
  } finally {
    quoteBusy.value = false
  }
}

async function loadOrders(): Promise<void> {
  const data = await listMyOrders({ page: page.value, pageSize: pageSize.value })
  orders.value = data.list
  orderTotal.value = data.total
}

async function refreshAccount(): Promise<void> {
  const next = await getAccount()
  account.value = next
  setAccountState(next)
}

async function loadAll(): Promise<void> {
  loading.value = true
  loadError.value = ''
  try {
    const [me, planData] = await Promise.all([getAccount(), listPlans()])
    account.value = me
    setAccountState(me)
    plans.value = planData.items
    const target =
      plans.value.find((item) => item.id === selectedPlanId.value) ??
      plans.value.find((item) => item.isRecommended) ??
      plans.value[0]
    if (target) await selectPlan(target.id)
    await loadOrders()
  } catch (err) {
    loadError.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

async function reloadOrders(): Promise<void> {
  try {
    await loadOrders()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  }
}

/** 下单 + 支付：演示环境直接模拟回调入账，真实渠道则跳转支付页 */
async function renew(): Promise<void> {
  if (!selectedPlanId.value) {
    store.notify('请先选择续费套餐', 'info')
    return
  }
  paying.value = true
  try {
    const order = await createOrder({
      planId: selectedPlanId.value,
      clientUuid: clientUuid.value,
    })
    const intent = await payOrder(order.orderNo)
    if (!intent.mock && intent.payUrl) {
      window.open(intent.payUrl, '_blank', 'noopener')
      store.notify('已跳转至支付页面，支付完成后回到本页刷新', 'info')
      return
    }
    const result = await mockPay(order.orderNo)
    clientUuid.value = newUuid()
    store.notify(`续费成功，有效期至 ${result.expireAt ?? '—'}`, 'success')
    await refreshAccount()
    await reloadOrders()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    paying.value = false
  }
}

async function payExisting(row: Record<string, unknown>): Promise<void> {
  const orderNo = String(row.orderNo ?? '')
  if (!orderNo) return
  busyOrderNo.value = orderNo
  try {
    const intent = await payOrder(orderNo)
    if (!intent.mock && intent.payUrl) {
      window.open(intent.payUrl, '_blank', 'noopener')
      store.notify('已跳转至支付页面', 'info')
      return
    }
    const result = await mockPay(orderNo)
    store.notify(`支付成功，有效期至 ${result.expireAt ?? '—'}`, 'success')
    await refreshAccount()
    await reloadOrders()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busyOrderNo.value = ''
  }
}

async function cancelExisting(row: Record<string, unknown>): Promise<void> {
  const orderNo = String(row.orderNo ?? '')
  if (!orderNo) return
  busyOrderNo.value = orderNo
  try {
    await cancelOrder(orderNo)
    store.notify('订单已取消', 'success')
    await reloadOrders()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    busyOrderNo.value = ''
  }
}

onMounted(loadAll)
</script>

<template>
  <CfgLayout page-id="SYS-14" :loading="loading" :error="loadError" @retry="loadAll">
    <template #head>
      <AppTag :tone="expireTone">{{ expireState }}</AppTag>
      <AppTag tone="neutral">到期日 {{ expireText }}</AppTag>
      <span class="cfg-muted">
        账号到期后仅保留续费、登录与消息入口，续费即时恢复全部功能。
      </span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" :loading="loading" @click="loadAll">刷新</CfgButton>
      <RouterLink class="cfg-link" to="/sys/SYS-03">用户管理</RouterLink>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">当前状态</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="cfg-row">
              <span>账号</span>
              <span class="cfg-mono">{{ account?.account ?? '—' }}</span>
            </div>
            <div class="cfg-row">
              <span>到期状态</span>
              <AppTag :tone="expireTone">{{ expireState }}</AppTag>
            </div>
            <div class="cfg-row">
              <span>到期日</span>
              <span class="cfg-mono">{{ expireText }}</span>
            </div>
            <div class="cfg-row">
              <span>剩余天数</span>
              <span>{{ daysText }}</span>
            </div>
            <div v-if="blocked" class="cfg-alert">
              <span class="cfg-alert__text">
                账号已到期，业务接口已被拦截。请选择下方套餐完成续费。
              </span>
            </div>
            <div v-else-if="accountState === 'SOON'" class="cfg-alert">
              <span class="cfg-alert__text">即将到期，建议提前续费避免生产中中断。</span>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">结算规则</div>
        <div class="cfg-panel__body">
          <div class="cfg-row">
            <span>顺延基准</span>
            <span class="cfg-muted">当前有效期与今天取较晚者</span>
          </div>
          <div class="cfg-row">
            <span>到期日</span>
            <span class="cfg-muted">按天顺延，含到期日当天</span>
          </div>
          <div class="cfg-row">
            <span>订单超时</span>
            <span class="cfg-muted">未支付订单自动关闭</span>
          </div>
          <div class="cfg-row">
            <span>发票</span>
            <span class="cfg-muted">联系客户成功经理</span>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-stack">
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          选择套餐
          <span class="cfg-muted">价格含税，按天折算顺延</span>
        </div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div v-for="plan in plans" :key="plan.id" class="cfg-panel" style="box-shadow: none">
              <div class="cfg-panel__body">
                <div class="cfg-row">
                  <div class="cfg-stack" style="gap: 2px; flex: 1">
                    <div class="cfg-inline" style="gap: var(--sp-2)">
                      <strong>{{ plan.name }}</strong>
                      <AppTag v-if="plan.isRecommended" tone="done" size="sm">推荐</AppTag>
                      <AppTag tone="neutral" size="sm">{{ plan.durationDays }} 天</AppTag>
                    </div>
                    <span class="cfg-field__hint">{{ plan.description ?? plan.code }}</span>
                  </div>
                  <span class="cfg-mono" style="font-weight: 600">
                    {{ yuan(plan.priceCents) }}
                  </span>
                  <CfgButton
                    :variant="plan.id === selectedPlanId ? 'primary' : 'secondary'"
                    size="sm"
                    @click="selectPlan(plan.id)"
                  >
                    {{ plan.id === selectedPlanId ? '已选择' : '选择' }}
                  </CfgButton>
                </div>
              </div>
            </div>
            <div v-if="!plans.length" class="cfg-muted">暂无在售套餐，请联系管理员上架。</div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          结算预览
          <span class="cfg-muted">确认后生成待支付订单</span>
        </div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="cfg-row">
              <span>套餐</span>
              <span>{{ quote?.planName ?? selectedPlan?.name ?? '—' }}</span>
            </div>
            <div class="cfg-row">
              <span>顺延天数</span>
              <span>{{ quote ? `${quote.durationDays} 天` : '—' }}</span>
            </div>
            <div class="cfg-row">
              <span>应付金额</span>
              <span class="cfg-mono">{{ quote ? yuan(quote.amountCents) : '—' }}</span>
            </div>
            <div class="cfg-row">
              <span>当前到期</span>
              <span class="cfg-mono">{{ quote?.expireAtBefore ?? expireText }}</span>
            </div>
            <div class="cfg-row">
              <span>续费后到期</span>
              <span class="cfg-mono">{{ quote?.expireAtAfter ?? '—' }}</span>
            </div>
            <div class="cfg-inline">
              <CfgButton
                variant="primary"
                icon="check"
                :loading="paying || quoteBusy"
                :disabled="!selectedPlanId"
                @click="renew"
              >
                {{ paying ? '支付中…' : '立即续费' }}
              </CfgButton>
              <span class="cfg-muted" style="font-size: var(--fs-12)">
                演示环境点击后自动完成支付；重复点击不会重复下单。
              </span>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          我的订单
          <span class="cfg-muted">共 {{ orderTotal }} 笔</span>
        </div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <AppTable
            :rows="orders as unknown as Record<string, unknown>[]"
            :columns="columns"
            row-key="orderNo"
            testid="sys-14-order-table"
            :empty="{ type: 'default', title: '还没有订单', description: '选择套餐后点击「立即续费」' }"
          >
            <template #cell-orderNo="{ value }">
              <span class="cfg-mono">{{ value }}</span>
            </template>
            <template #cell-amountCents="{ value }">
              <span class="cfg-mono">{{ yuan(Number(value)) }}</span>
            </template>
            <template #cell-status="{ value }">
              <AppTag :tone="orderTone(String(value))" size="sm">
                {{ orderStatusLabel(String(value)) }}
              </AppTag>
            </template>
            <template #cell-createdAt="{ value }">
              <span class="cfg-muted">{{ shortTime(value) }}</span>
            </template>
            <template #cell-expireAtAfter="{ value }">
              <span class="cfg-mono">{{ formatExpire(value as string | null) }}</span>
            </template>
            <template #cell-ops="{ row }">
              <div class="cfg-ops">
                <CfgAction
                  v-if="row.status === 'PENDING'"
                  tone="brand"
                  icon="check"
                  :disabled="busyOrderNo === row.orderNo"
                  @click.stop="payExisting(row)"
                >
                  支付
                </CfgAction>
                <CfgAction
                  v-if="row.status === 'PENDING'"
                  tone="warn"
                  icon="close"
                  :disabled="busyOrderNo === row.orderNo"
                  @click.stop="cancelExisting(row)"
                >
                  取消
                </CfgAction>
                <span v-if="row.status !== 'PENDING'" class="cfg-muted">—</span>
              </div>
            </template>
          </AppTable>
          <div style="display: flex; justify-content: flex-end; padding: var(--sp-2) var(--sp-3)">
            <AppPagination
              v-model:page="page"
              v-model:page-size="pageSize"
              :total="orderTotal"
              @change="reloadOrders()"
            />
          </div>
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">到期后会发生什么</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <div class="cfg-row">
              <span>登录</span>
              <span class="cfg-muted">可登录，只进续费中心</span>
            </div>
            <div class="cfg-row">
              <span>业务接口</span>
              <span class="cfg-muted">返回 40201，页面提示续费</span>
            </div>
            <div class="cfg-row">
              <span>数据</span>
              <span class="cfg-muted">完整保留，续费即恢复</span>
            </div>
            <div class="cfg-row">
              <span>消息</span>
              <span class="cfg-muted">到期前 7/3/1 天提醒</span>
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">需要帮助</div>
        <div class="cfg-panel__body">
          <div class="cfg-stack">
            <RouterLink class="cfg-link" to="/sys/SYS-05">查看操作日志</RouterLink>
            <RouterLink class="cfg-link" to="/sys/SYS-06">消息通知设置</RouterLink>
            <span class="cfg-muted" style="font-size: var(--fs-12)">
              对公转账 / 合同续签请联系客户成功经理，到账后由管理员在用户管理中延长有效期。
            </span>
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>
