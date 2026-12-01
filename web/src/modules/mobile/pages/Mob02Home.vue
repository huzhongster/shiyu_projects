<script setup lang="ts">
/**
 * MOB-02 工人端首页。
 *
 * 工人的手机不是后台，是「工具」：开机只回答三个问题——
 * 我今天挣了多少、我还有多少活、下一件事点哪里。
 * 因此首屏只有一个主按钮（扫码开工）+ 一张收入卡 + 我的任务入口，
 * 其余能力收进三宫格，避免工人翻菜单。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { mobileApi, type MobileHome } from '@/services/mobileApi'
import { errorMessage } from '@/modules/cfg/composables/useAsyncData'

const router = useRouter()

const loading = ref(false)
const data = ref<MobileHome | null>(null)
const error = ref('')

const wage = computed(() => data.value?.myWage ?? null)
const bound = computed(() => wage.value?.bound === true)
const taskTotal = computed(() => data.value?.tasks?.total ?? 0)
const recent = computed(() => data.value?.recentReports ?? [])

function money(value: number | null | undefined): string {
  return (value ?? 0).toFixed(2)
}

function go(path: string): void {
  void router.push(path)
}

async function load(): Promise<void> {
  loading.value = true
  try {
    data.value = await mobileApi.home()
    error.value = ''
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

function scan(): void {
  go('/mobile/MOB-03')
}

/** 工人只关心「通过了吗」，不需要看到 PENDING 这种内部枚举。 */
const APPROVE_TEXT: Record<string, string> = {
  PENDING: '待审核',
  APPROVED: '已通过',
  REJECTED: '被驳回',
  DRAFT: '草稿',
}

function reportOf(row: { reportDate?: string | null; approveStatus?: string | null }): string {
  const day = (row.reportDate ?? '').slice(5)
  const state = APPROVE_TEXT[row.approveStatus ?? ''] ?? '已提交'
  return day ? `${day} · ${state}` : state
}

/** 后台数量是 `30.0000`，手机上这位小数没有意义。 */
function qty(value: number | string | null | undefined): string {
  const num = Number(value ?? 0)
  return Number.isInteger(num) ? String(num) : num.toFixed(2)
}

onMounted(() => void load())

defineExpose({ reload: load })
</script>

<template>
  <div class="mob-home" data-testid="mob-home">
    <!-- 收入卡：今天是主数字，本月与待审批作为背景信息 -->
    <section class="mob-wage" :class="{ 'is-unbound': !bound }" data-testid="mob-wage-card">
      <header class="mob-wage__head">
        <span>{{ bound ? '今天挣了' : '今日收入' }}</span>
        <button type="button" class="mob-wage__refresh" :disabled="loading" @click="load">
          {{ loading ? '刷新中' : '刷新' }}
        </button>
      </header>
      <div class="mob-wage__num">
        <em>¥</em>{{ money(wage?.today) }}
      </div>
      <div class="mob-wage__foot">
        <span>本月 ¥{{ money(wage?.month) }}</span>
        <span v-if="wage?.pendingApprovals">待审批 {{ wage.pendingApprovals }} 单</span>
        <span v-else>已全部入账</span>
      </div>
      <p v-if="!bound" class="mob-wage__bind">
        还没绑定工牌，收入统计不到你。
        <button type="button" @click="go('/mobile/MOB-01')">去绑定</button>
      </p>
    </section>

    <!-- 唯一主按钮 -->
    <button type="button" class="mob-scan" data-testid="mob-scan-btn" @click="scan">
      <span class="mob-scan__icon" aria-hidden="true">▣</span>
      <span class="mob-scan__text">
        <strong>扫码开工</strong>
        <small>扫工单 / 工序码，两步报完</small>
      </span>
      <span class="mob-scan__arrow" aria-hidden="true">→</span>
    </button>

    <!-- 语音：给戴手套、手上有油、懒得打字的场景留的第二条路 -->
    <button type="button" class="mob-voice-entry" data-testid="mob-voice-entry" @click="go('/mobile/MOB-08')">
      <span class="mob-voice-entry__icon" aria-hidden="true">🎙</span>
      <span class="mob-voice-entry__text">
        <strong>说一句就报工</strong>
        <small>返工、不良也能直接说</small>
      </span>
      <span class="mob-voice-entry__arrow" aria-hidden="true">→</span>
    </button>

    <p v-if="error" class="mob-home__error">{{ error }}</p>

    <!-- 我的任务 -->
    <button type="button" class="mob-tasks" data-testid="mob-task-entry" @click="go('/mobile/MOB-04')">
      <span>我的任务</span>
      <span class="mob-tasks__count">{{ taskTotal }}<i>项</i></span>
    </button>

    <!-- 三宫格 -->
    <nav class="mob-grid">
      <button type="button" @click="go('/mobile/MOB-06')">
        <span aria-hidden="true">¥</span>
        <strong>我的工资</strong>
      </button>
      <button type="button" @click="go('/mobile/MOB-07')">
        <span aria-hidden="true">▤</span>
        <strong>图纸查看</strong>
      </button>
      <button type="button" @click="go('/mobile/MOB-01')">
        <span aria-hidden="true">◍</span>
        <strong>工牌绑定</strong>
      </button>
    </nav>

    <!-- 最近报工 -->
    <section class="mob-recent">
      <header>
        <strong>最近报工</strong>
        <button type="button" @click="scan">去报工</button>
      </header>
      <p v-if="loading && !recent.length" class="mob-recent__hint">加载中…</p>
      <p v-else-if="!recent.length" class="mob-recent__hint">今天还没有报工记录</p>
      <ul v-else>
        <li v-for="row in recent" :key="row.id">
          <div class="mob-recent__main">
            <span class="mob-recent__no">{{ row.woNo || row.reportNo }}</span>
            <span class="mob-recent__qty">{{ qty(row.goodQty) }} 件</span>
          </div>
          <div class="mob-recent__meta">
            <span>{{ reportOf(row) }}</span>
            <span>¥{{ money(Number(row.wageAmount ?? 0)) }}</span>
          </div>
        </li>
      </ul>
    </section>
  </div>
</template>

<style scoped>
.mob-home {
  display: flex;
  flex-direction: column;
  gap: var(--mob-gap);
}

/* 收入卡 */
.mob-wage {
  padding: var(--mob-pad);
  border-radius: 14px;
  background: linear-gradient(135deg, var(--brand-600), var(--brand-500));
  color: #fff;
  box-shadow: 0 8px 22px rgb(242 104 31 / 22%);
}

.mob-wage.is-unbound {
  background: linear-gradient(135deg, var(--fill-1), var(--surface));
  color: var(--text-1);
  box-shadow: none;
  border: 1px dashed var(--line-strong);
}

.mob-wage__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: var(--mob-t-s);
  opacity: 0.9;
}

.mob-wage__refresh {
  padding: 2px 10px;
  border: 1px solid currentcolor;
  border-radius: var(--r-full);
  background: transparent;
  color: inherit;
  font-size: var(--mob-t-xs);
  opacity: 0.75;
}

.mob-wage__num {
  margin: 6px 0 4px;
  font-size: var(--mob-t-num-xl);
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.05;
}

.mob-wage__num em {
  margin-right: 2px;
  font-size: var(--mob-t-l);
  font-style: normal;
  opacity: 0.85;
}

.mob-wage__foot {
  display: flex;
  gap: var(--sp-3);
  font-size: var(--mob-t-xs);
  opacity: 0.88;
}

.mob-wage__bind {
  margin: var(--sp-2) 0 0;
  padding-top: var(--sp-2);
  border-top: 1px solid var(--line);
  font-size: var(--mob-t-xs);
  color: var(--text-2);
}

.mob-wage__bind button {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--brand-600);
  font-size: inherit;
  font-weight: 600;
  text-decoration: underline;
}

/* 主按钮 */
.mob-scan {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  width: 100%;
  min-height: 76px;
  padding: 0 var(--mob-pad);
  border: 0;
  border-radius: 14px;
  background: var(--fill-1);
  color: var(--text-1);
  text-align: left;
  transition: transform var(--dur-fast) var(--ease-standard);
}

.mob-scan:active {
  transform: scale(0.985);
}

.mob-scan__icon {
  display: grid;
  place-items: center;
  width: 40px;
  height: 40px;
  border-radius: 10px;
  background: var(--brand-500);
  color: #fff;
  font-size: 20px;
}

.mob-scan__text {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 2px;
}

.mob-scan__text strong {
  font-size: var(--mob-t-l);
}

.mob-scan__text small {
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}

.mob-scan__arrow {
  color: var(--text-3);
  font-size: var(--mob-t-l);
}

/* 语音入口：比扫码轻一档，用描边强调「另一种报工方式」 */
.mob-voice-entry {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  width: 100%;
  min-height: 64px;
  padding: 0 var(--mob-pad);
  border: 1px solid var(--brand-500);
  border-radius: 14px;
  background: var(--surface);
  color: var(--text-1);
  text-align: left;
  transition: transform var(--dur-fast) var(--ease-standard);
}

.mob-voice-entry:active {
  transform: scale(0.985);
}

.mob-voice-entry__icon {
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  border-radius: 10px;
  background: var(--fill-1);
  font-size: 18px;
}

.mob-voice-entry__text {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.mob-voice-entry__text strong {
  font-size: var(--mob-t);
}

.mob-voice-entry__text small {
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}

.mob-voice-entry__arrow {
  color: var(--brand-500);
  font-size: var(--mob-t-l);
}

/* 我的任务 */
.mob-tasks {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  min-height: var(--touch-min);
  padding: 14px var(--mob-pad);
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface);
  color: var(--text-1);
  font-size: var(--mob-t);
}

.mob-tasks__count {
  color: var(--brand-600);
  font-size: var(--mob-t-xl);
  font-weight: 700;
}

.mob-tasks__count i {
  margin-left: 2px;
  font-size: var(--mob-t-xs);
  font-style: normal;
  font-weight: 400;
  color: var(--text-3);
}

/* 三宫格 */
.mob-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: var(--mob-gap);
}

.mob-grid button {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  min-height: 76px;
  padding: 12px 0;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface);
  color: var(--text-1);
}

.mob-grid button span {
  font-size: 18px;
  color: var(--brand-500);
}

.mob-grid button strong {
  font-size: var(--mob-t-xs);
  font-weight: 500;
}

/* 最近报工 */
.mob-recent {
  padding: 12px var(--mob-pad);
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface);
}

.mob-recent header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
  font-size: var(--mob-t-s);
}

.mob-recent header button {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--brand-600);
  font-size: var(--mob-t-xs);
}

.mob-recent__hint {
  margin: 4px 0;
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}

.mob-recent ul {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.mob-recent li {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line);
  font-size: var(--mob-t-s);
}

.mob-recent li:last-child {
  padding-bottom: 0;
  border-bottom: 0;
}

.mob-recent__main {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
}

.mob-recent__no {
  font-weight: 600;
}

.mob-recent__qty {
  color: var(--text-2);
}

.mob-recent__meta {
  display: flex;
  justify-content: space-between;
  color: var(--text-3);
  font-size: var(--mob-t-xs);
}

.mob-home__error {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--danger-soft);
  color: var(--danger);
  font-size: var(--mob-t-xs);
}
</style>
