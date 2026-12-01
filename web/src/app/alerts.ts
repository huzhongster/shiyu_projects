/**
 * 全局告警弹窗队列。
 *
 * 首页/AI 识别出的风险最终都会落到 `notification` 表（安灯上报、工单超期、
 * 质量异常…）。这里轮询「我」的未读通知，把 **非 INFO** 级别的挑出来做成
 * 右下角弹窗，让管理者不必盯着看板也能第一时间知道。
 *
 * 关键设计：
 * - 只弹「没弹过」的：已弹 id 记在 sessionStorage，刷新页面不重复打扰；
 * - 最多同时堆 3 条，旧的自动出队；
 * - 页面不可见（`document.hidden`）时暂停轮询，回来立刻补一次；
 * - 任何异常都静默吞掉——告警系统坏了不能把主界面带崩。
 */
import { ref } from 'vue'

import { notificationsApi, type Notification } from '@/services/sysApi'

/** 一条待弹窗的告警。 */
export interface AlertItem {
  id: number
  title: string
  content: string
  level: string
  category: string
  link: string | null
  createdAt: string
}

const SEEN_KEY = 'ui.alerts.seen'
const MAX_QUEUE = 3
/** 只有这些级别会主动弹窗（INFO 只进站内信，不打扰）。 */
const POPUP_LEVELS = new Set(['WARN', 'ERROR', 'CRITICAL', 'HIGH'])

/** 右下角当前展示的告警（最多 3 条，新的在前）。 */
export const alertQueue = ref<AlertItem[]>([])

/** 已弹过的通知 id（含本会话内「知道了」的）。 */
let seen: Set<number> | null = null

function loadSeen(): Set<number> {
  if (seen) return seen
  const set = new Set<number>()
  try {
    const raw = sessionStorage.getItem(SEEN_KEY)
    if (raw) {
      const parsed = JSON.parse(raw) as unknown
      if (Array.isArray(parsed)) parsed.forEach((id) => set.add(Number(id)))
    }
  } catch {
    /* 隐私模式 / 配额满：退化成内存去重 */
  }
  seen = set
  return set
}

function saveSeen(): void {
  try {
    sessionStorage.setItem(SEEN_KEY, JSON.stringify([...loadSeen()].slice(-200)))
  } catch {
    /* ignore */
  }
}

function toAlert(row: Notification): AlertItem {
  return {
    id: Number(row.id),
    title: String(row.title ?? '风险提醒'),
    content: String(row.content ?? ''),
    level: String(row.level ?? 'INFO').toUpperCase(),
    category: String(row.category ?? 'SYSTEM'),
    link: row.link ?? null,
    createdAt: String(row.createdAt ?? ''),
  }
}

let polling = false
let timer: ReturnType<typeof setInterval> | null = null

/** 拉一次未读告警，把新出现的推入弹窗队列。 */
export async function pollAlerts(): Promise<void> {
  if (polling) return
  polling = true
  try {
    const page = await notificationsApi.list({ isRead: 0, page: 1, pageSize: 20 })
    const rows = (page?.list ?? []) as Notification[]
    const marks = loadSeen()
    const fresh = rows
      .map(toAlert)
      .filter((item) => Number.isFinite(item.id) && item.id > 0)
      .filter((item) => POPUP_LEVELS.has(item.level))
      .filter((item) => !marks.has(item.id))
    if (!fresh.length) return
    fresh.forEach((item) => marks.add(item.id))
    saveSeen()
    const merged = [...fresh, ...alertQueue.value.filter((item) => !marks.has(item.id))]
    const dedup: AlertItem[] = []
    merged.forEach((item) => {
      if (!dedup.some((row) => row.id === item.id)) dedup.push(item)
    })
    alertQueue.value = dedup.slice(0, MAX_QUEUE)
  } catch {
    /* 静默：告警通道不可用不影响页面 */
  } finally {
    polling = false
  }
}

/** 关闭一条弹窗（不标记已读，只是不再弹）。 */
export function dismissAlert(id: number): void {
  alertQueue.value = alertQueue.value.filter((item) => item.id !== id)
  loadSeen().add(Number(id))
  saveSeen()
}

/** 「知道了」：关闭并标记已读。 */
export async function ackAlert(id: number): Promise<void> {
  dismissAlert(id)
  try {
    await notificationsApi.markRead([Number(id)])
  } catch {
    /* ignore */
  }
}

/** 开始轮询（重复调用只生效一次）。 */
export function startAlertPolling(intervalMs = 30000): void {
  if (timer !== null) return
  void pollAlerts()
  timer = setInterval(() => {
    if (typeof document !== 'undefined' && document.hidden) return
    void pollAlerts()
  }, Math.max(5000, intervalMs))
}

/** 停止轮询。 */
export function stopAlertPolling(): void {
  if (timer !== null) {
    clearInterval(timer)
    timer = null
  }
}

/** 登录/切换账号时清空弹窗与去重记录。 */
export function resetAlerts(): void {
  alertQueue.value = []
  seen = new Set()
  saveSeen()
}
