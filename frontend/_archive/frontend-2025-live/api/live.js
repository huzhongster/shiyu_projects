/**
 * 产线实时接口（`/api/v1/live`）。
 *
 * 后端只有两个端点，共用同一套统计口径：
 * - `GET /live/snapshot`        —— 一屏用的全部实时数据（KPI / 工位 / 设备 / 事件 / 趋势）
 * - `GET /live/stations/{code}` —— 单个工位下钻
 *
 * **三条必须遵守的约定**（照抄后端口径，不要在前端重算）：
 *
 * 1. `anchor.is_stale === true` 表示业务数据落后数据库时钟 —— 页面必须把
 *    「数据时刻」和「第 N 次刷新」一起显示。本项目的演示库是冻结的，这个标志
 *    恒为 true，用户能看到的「正在更新」只有轮询次数；
 * 2. 数值可能是 `null`（窗口内没有样本），界面显示 `—`，**不要** `|| 0`；
 * 3. `parts` 没包含的段落整段不返回，对应 KPI 是 `null` 而不是 0。
 *
 * 轮询本身不在这里做，见 `composables/useLivePoll.js`。
 */
import { httpGet } from './http';

const BASE = '/api/v1/live';

/** 5 条 SQL 走 5 个新连接，实测 ~50ms；留 15s 给库抖动 */
export const LIVE_TIMEOUT = 15000;

/** 允许的取数窗口（分钟），与后端 `WINDOW_MINUTES` 保持一致 */
export const WINDOW_MINUTES = [480, 1440, 4320, 10080];

/**
 * 默认 24h。实测顶层已完成工序只有 ~33 条/天，摊到 12 个工位每工位 3~10 条；
 * 1~2 小时的窗口里经常一条都没有，所以最小档位是 8 小时。
 */
export const DEFAULT_WINDOW_MIN = 1440;

/** 轮询间隔（秒）。3s 是后端 1.5s 单飞缓存的两倍，再快只是白连数据库 */
export const INTERVALS = [3, 5, 10, 30];

export const DEFAULT_INTERVAL = 5;

/** 时间锚点：`auto` = 5 张表最新业务时间的最大值；`now` = 数据库 GETDATE() */
export const ANCHOR_MODES = ['auto', 'now'];

export const DEFAULT_ANCHOR = 'auto';

/**
 * 取实时快照。
 * @param {{
 *   anchor?: 'auto'|'now',
 *   windowMin?: number,
 *   parts?: string|string[],
 *   bust?: boolean,
 *   signal?: AbortSignal,
 * }} opts
 *   `parts` 传数组或逗号串均可（`['kpis']` / `'kpis,stations'`），
 *   显式传 `null`/`'all'` 表示全给；总览页顶部的实时带只要 `kpis`。
 */
export const getLiveSnapshot = ({
  anchor = DEFAULT_ANCHOR,
  windowMin = DEFAULT_WINDOW_MIN,
  parts = 'all',
  bust = false,
  signal,
} = {}) =>
  httpGet(
    `${BASE}/snapshot`,
    {
      anchor,
      window_min: windowMin,
      parts: Array.isArray(parts) ? parts.join(',') : parts,
      bust: bust ? 1 : null,
    },
    { timeout: LIVE_TIMEOUT, signal }
  );

/**
 * 取单个工位明细。
 * @param {string} code 工位编号（大小写不敏感，后端统一转大写）
 * @param {{anchor?: string, windowMin?: number, bust?: boolean, signal?: AbortSignal}} [opts]
 */
export const getStationDetail = (
  code,
  { anchor = DEFAULT_ANCHOR, windowMin = DEFAULT_WINDOW_MIN, bust = false, signal } = {}
) =>
  httpGet(
    `${BASE}/stations/${encodeURIComponent(String(code || '').trim())}`,
    { anchor, window_min: windowMin, bust: bust ? 1 : null },
    { timeout: LIVE_TIMEOUT, signal }
  );

/**
 * 窗口档位 → i18n key 的对照。文案放在语言包里（中英都要），
 * 组件里用 `t(WINDOW_LABEL[minutes])` 取。
 */
export const WINDOW_LABEL = {
  480: '8 小时',
  1440: '24 小时',
  4320: '3 天',
  10080: '7 天',
};

/** 把任意输入吸附到最近的合法档位（后端也会吸附，这里只是让高亮一致） */
export function normalizeWindow(minutes) {
  const n = Number(minutes);
  if (!Number.isFinite(n) || n <= 0) return DEFAULT_WINDOW_MIN;
  let best = WINDOW_MINUTES[0];
  for (const item of WINDOW_MINUTES) {
    if (Math.abs(item - n) < Math.abs(best - n)) best = item;
  }
  return best;
}
