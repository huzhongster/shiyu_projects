<script setup lang="ts">
/**
 * MOB-06 我的工资。
 *
 * 工人对工资的信任来自「可对账」：每天一行、件数与金额对得上，
 * 而不是只给一个总数。调整项（加/扣）单独一行，避免工人以为系统算错。
 * 未绑定工牌时后端返回 40303，这里不报错，改成引导去绑定。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { ApiError } from '@/services/http'
import { mobileApi, type WageDailyRow } from '@/services/mobileApi'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'

const router = useRouter()

const month = ref(new Date().toISOString().slice(0, 7))
const loading = ref(false)
const error = ref('')
const needBind = ref(false)
const rows = ref<WageDailyRow[]>([])
const total = ref(0)
const count = ref(0)

const maxAmount = computed(() =>
  rows.value.reduce((max, row) => Math.max(max, Number(row.totalAmount ?? 0)), 0) || 1,
)

function amount(value: number | string | undefined | null): string {
  return Number(value ?? 0).toFixed(2)
}

/** 件数不保留四位小数：车间里看到 `11.0000 件` 会觉得系统没做完。 */
function qty(value: number | string | undefined | null): string {
  const num = Number(value ?? 0)
  return Number.isInteger(num) ? String(num) : num.toFixed(2)
}

function barWidth(row: WageDailyRow): string {
  const ratio = Number(row.totalAmount ?? 0) / maxAmount.value
  return `${Math.max(4, Math.round(ratio * 100))}%`
}

function dayText(value: string): string {
  const text = String(value ?? '')
  return text.length >= 10 ? text.slice(5) : text
}

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  needBind.value = false
  try {
    const data = await mobileApi.mineWage({ month: month.value })
    rows.value = data.list ?? []
    total.value = Number(data.total ?? 0)
    count.value = Number(data.count ?? 0)
  } catch (err) {
    if (err instanceof ApiError && err.code === 40303) {
      needBind.value = true
      rows.value = []
      total.value = 0
      count.value = 0
    } else {
      error.value = errorMessage(err)
    }
  } finally {
    loading.value = false
  }
}

onMounted(() => void load())
</script>

<template>
  <div class="mob-wage-page" data-testid="mob-wage-page">
    <section class="mob-wage-sum">
      <label>
        <input v-model="month" type="month" data-testid="mob-wage-month" @change="load" />
      </label>
      <div class="mob-wage-sum__num">¥{{ amount(total) }}</div>
      <p class="mob-wage-sum__meta">{{ count }} 天有工资记录 · 已结月不可改</p>
    </section>

    <p v-if="needBind" class="mob-tip" data-testid="mob-wage-need-bind">
      当前账号还没绑定工牌，看不到个人工资。
      <button type="button" @click="router.push('/mobile/MOB-01')">去绑定</button>
    </p>
    <p v-else-if="error" class="mob-alert">{{ error }}</p>
    <p v-else-if="loading" class="mob-hint">加载中…</p>
    <p v-else-if="!rows.length" class="mob-hint">这个月还没有工资记录</p>

    <ul v-if="rows.length" class="mob-wage-list">
      <li v-for="row in rows" :key="row.id">
        <div class="mob-wage-row__top">
          <strong>{{ dayText(row.workDate) }}</strong>
          <span class="mob-wage-row__amount">¥{{ amount(row.totalAmount) }}</span>
        </div>
        <div class="mob-wage-row__bar"><i :style="{ width: barWidth(row) }" /></div>
        <div class="mob-wage-row__meta">
          <span v-if="Number(row.pieceQty ?? 0)">计件 {{ qty(row.pieceQty) }} 件 · ¥{{ amount(row.pieceAmount) }}</span>
          <span v-if="Number(row.timeAmount ?? 0)">计时 ¥{{ amount(row.timeAmount) }}</span>
          <span v-if="Number(row.adjustAmount ?? 0)">加项 +{{ amount(row.adjustAmount) }}</span>
          <span v-if="Number(row.deductAmount ?? 0)" class="is-deduct">扣项 -{{ amount(row.deductAmount) }}</span>
          <span v-if="row.reportCount">{{ row.reportCount }} 单</span>
        </div>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.mob-wage-page {
  display: flex;
  flex-direction: column;
  gap: var(--mob-gap);
}

.mob-wage-sum {
  padding: var(--mob-pad);
  border-radius: 14px;
  background: linear-gradient(135deg, var(--brand-600), var(--brand-500));
  color: #fff;
}

.mob-wage-sum input {
  padding: 4px 8px;
  border: 1px solid rgba(255 255 255 / 45%);
  border-radius: 8px;
  background: transparent;
  color: #fff;
  font-size: var(--mob-t-xs);
  color-scheme: dark;
}

.mob-wage-sum__num {
  margin-top: 8px;
  font-size: var(--mob-t-num-xl);
  font-weight: 700;
}

.mob-wage-sum__meta {
  margin: 2px 0 0;
  font-size: var(--mob-t-xs);
  opacity: 0.88;
}

.mob-wage-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.mob-wage-list li {
  padding: 12px var(--mob-pad);
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface);
}

.mob-wage-row__top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
}

.mob-wage-row__amount {
  color: var(--brand-600);
  font-size: var(--mob-t-l);
  font-weight: 700;
}

.mob-wage-row__bar {
  height: 4px;
  margin: 8px 0;
  border-radius: var(--r-full);
  background: var(--fill-1);
  overflow: hidden;
}

.mob-wage-row__bar i {
  display: block;
  height: 100%;
  border-radius: var(--r-full);
  background: linear-gradient(90deg, var(--brand-400), var(--brand-500));
}

.mob-wage-row__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}

.mob-wage-row__meta .is-deduct {
  color: var(--danger);
}

.mob-tip {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  padding: 12px;
  border: 1px dashed var(--line-strong);
  border-radius: 10px;
  color: var(--text-2);
  font-size: var(--mob-t-s);
}

.mob-tip button {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--brand-600);
  font-size: inherit;
  font-weight: 600;
  text-decoration: underline;
}

.mob-alert {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--danger-soft);
  color: var(--danger);
  font-size: var(--mob-t-xs);
}

.mob-hint {
  margin: 0;
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}
</style>
