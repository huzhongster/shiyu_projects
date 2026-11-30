/**
 * 平台总览看板：一次请求拿全一屏内容。
 *
 * 后端把 KPI / OEE / 趋势 / 工站排行 / 在制折在**同一个响应**里，所以前端只有
 * 一个 loading 态，不会出现「产量是 10:00 的、良率是 10:02 的」这种拼不成一屏
 * 的数据组合。
 *
 * 两条必须遵守的约定：
 * 1. 数值可能是 `null` —— 表示「算不出来」（窗口内没有下线、跨度为 0 等），
 *    界面上要显示 `—`，**不要**用 `|| 0` 兜底成 0；
 * 2. `kpi.comparable === false` 时 `prev / delta` 不可信（上一个窗口早于全部
 *    历史数据），界面应显示「无历史可比」，不要显示一个 +2824% 的假环比。
 */
import { httpGet } from './http';

const BASE = '/api/v1/dashboard';

/** 看板要跨 6 张表跑聚合 SQL，默认 15s 太紧 */
export const DASHBOARD_TIMEOUT = 30000;

/** 允许的时间窗（与后端 `WINDOW_DAYS` 保持一致） */
export const WINDOW_DAYS = [1, 7, 30];

export const DEFAULT_DAYS = 7;

/**
 * 取看板数据。
 * @param {{days?: number, bust?: boolean}} opts
 *   `days` 只接受 1/7/30（其它值后端回落到 7）；
 *   `bust: true` 绕过服务端 60s 缓存 —— 只给「刷新」按钮用。
 */
export const getDashboardOverview = ({ days = DEFAULT_DAYS, bust = false } = {}) =>
  httpGet(
    `${BASE}/overview`,
    { days, bust: bust ? 1 : null },
    { timeout: DASHBOARD_TIMEOUT }
  );
