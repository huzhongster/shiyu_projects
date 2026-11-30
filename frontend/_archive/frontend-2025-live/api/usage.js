/**
 * 用量与人效：token / 成本 / 请求明细 / AI 人效换算。
 *
 * **`cost` 与 `saved_hours` 可能是 `null`，不是 0。** 后端在没配单价、
 * 或在没配换算假设时明确回 `null` / `configured: false`，表示「不知道」。
 * 页面必须渲染成「未配置」，绝不能把 `null` 当 0 显示成「¥0.00」——
 * 那会让管理层以为这个月的 AI 花费真是零。
 */
import { httpGet, httpPost } from './http';

const BASE = '/api/v1/usage';
const EFF = '/api/v1/efficiency';

/** 用量总览（`days: 0` = 不限时间） */
export const getUsageSummary = ({ days = 30, threadId = '' } = {}) =>
  httpGet(`${BASE}/summary`, threadId ? { days, thread_id: threadId } : { days });

/**
 * 用量趋势。
 * @param {{granularity?:'day'|'week'|'month'|'hour', days?:number, threadId?:string, kind?:string}} [q]
 * @returns {Promise<{points:Array, __meta:{total,granularity,days,thread_id}}>}
 */
export const getUsageTrend = ({ granularity = 'day', days = 30, threadId = '', kind = '' } = {}) =>
  httpGet(`${BASE}/trend`, { granularity, days, thread_id: threadId, kind });

/** 用量明细（新→旧，可分页）。`okOnly` / `failedOnly` 二选一 */
export const listUsageRequests = ({
  limit = 50,
  offset = 0,
  threadId = '',
  okOnly = false,
  failedOnly = false,
  days = 0,
} = {}) =>
  httpGet(`${BASE}/requests`, {
    limit,
    offset,
    thread_id: threadId,
    ok_only: okOnly ? 'true' : 'false',
    failed_only: failedOnly ? 'true' : 'false',
    days,
  });

/** 单价表。没配就是没配 —— 返回里 `configured: false`，不要编一个默认价 */
export const getPricing = () => httpGet(`${BASE}/pricing`);

/** 按模型估算成本（未配单价时 `cost` 为 `null`） */
export const getCost = (days = 30) => httpGet(`${BASE}/cost`, { days });

/** 清理老用量记录（默认 `dryRun: true`） */
export const purgeUsage = ({ days = 180, dryRun = true } = {}) =>
  httpPost(`${BASE}/purge?days=${days}&dry_run=${dryRun ? 'true' : 'false'}`);

/* ── 人效 ───────────────────────────────────────────────────── */

/** AI 人效总览。`assumptions` 与 `disclaimer` 必须原样展示（换算是估算，不是考勤） */
export const getEfficiencySummary = (days = 30) => httpGet(`${EFF}/summary`, { days });

/** 按会话的人效分布 */
export const getEfficiencyThreads = ({ days = 30, limit = 20 } = {}) =>
  httpGet(`${EFF}/threads`, { days, limit });

/** 24 小时使用分布（看班次：白班/夜班谁在用） */
export const getEfficiencyHourly = (days = 30) => httpGet(`${EFF}/hourly`, { days });
