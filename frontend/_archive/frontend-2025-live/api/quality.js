/**
 * 质量：规范限账本 / 过程能力（Cpk·Ppk）/ I-MR 控制图 / 质量总览。
 *
 * **读这些接口时必须先看 `status`，而不是看有没有异常。**
 *
 * 后端用状态字段表达「算不出来」，因为「算不出来」往往不是 bug：
 * - `ok`                    正常
 * - `spec_missing`          没配规格限，先去 `/quality/specifications` 配
 * - `insufficient_samples`  样本不足（n < 2，或 < 30 带 warning）
 * - `constant_column`       整列同值，σ=0，Cp/Cpk 无定义
 * - `not_analyzable`        列里没有可用数值（全空 / 文本）
 * - `insufficient_history`  趋势 / 控制图没有足够历史快照
 *
 * 页面应该把非 `ok` 渲染成「暂无能力 + 原因 + 下一步动作」，**不是红色报错**。
 */
import { httpDelete, httpGet, httpPost, httpPut } from './http';

const BASE = '/api/v1/quality';
const enc = encodeURIComponent;

/** 能力 / 控制图要扫数据，给足超时 */
export const QUALITY_TIMEOUT = 120000;

/** 允许出现在 `group_by` 里的分隔写法统一成逗号 —— 后端只认逗号 */
const joinGroups = (groupBy) =>
  Array.isArray(groupBy) ? groupBy.filter(Boolean).join(',') : String(groupBy || '');

/* ── 规范限账本 ─────────────────────────────────────────────── */

/** 规格列表（可按表 / 关键词过滤） */
export const listSpecs = ({ table = '', keyword = '' } = {}) =>
  httpGet(`${BASE}/specifications`, { table, keyword });

/** 覆盖率：数值列里有多少已配限值 */
export const getSpecCoverage = (table = '') =>
  httpGet(`${BASE}/specifications/coverage`, table ? { table } : undefined);

/** 限值变更历史（新→旧） */
export const getSpecHistory = ({ table = '', column = '', limit = 100 } = {}) =>
  httpGet(`${BASE}/specifications/history`, { table, column, limit });

/** 单条规格（不存在时抛 404 `NOT_FOUND`，页面据此显示「未配置」） */
export const getSpec = (table, column) =>
  httpGet(`${BASE}/specifications/${enc(table)}/${enc(column)}`);

/** 新增 / 覆盖一条规格 */
export const createSpec = ({ table, column, lsl = null, usl = null, target = null, unit = '', note = '' }) =>
  httpPost(`${BASE}/specifications`, { table, column, lsl, usl, target, unit, note });

/** 修改（留痕） */
export const updateSpec = (table, column, body) =>
  httpPut(`${BASE}/specifications/${enc(table)}/${enc(column)}`, body || {});

/** 删除（留痕） */
export const deleteSpec = (table, column) =>
  httpDelete(`${BASE}/specifications/${enc(table)}/${enc(column)}`);

/* ── 过程能力 ───────────────────────────────────────────────── */

/**
 * 计算 Cpk / Ppk 并写快照。
 * `lsl` / `usl` 不传就用账本里的值；都没有 → 返回 `status: 'spec_missing'`。
 */
export const computeCapability = ({
  table,
  column,
  lsl = null,
  usl = null,
  target = null,
  groupBy = '',
  where = '',
  startTime = '',
  endTime = '',
  maxRows = 5000,
  persist = true,
}) =>
  httpPost(
    `${BASE}/capability`,
    {
      table,
      column,
      lsl,
      usl,
      target,
      group_by: joinGroups(groupBy),
      where,
      start_time: startTime,
      end_time: endTime,
      max_rows: maxRows,
      persist,
    },
    { timeout: QUALITY_TIMEOUT },
  );

/** 能力看板：每列最新快照，Cpk 升序（最差的在最前） */
export const getCapabilityDashboard = (limit = 100) =>
  httpGet(`${BASE}/capability/dashboard`, { limit });

/** 能力趋势（读快照，不重算） */
export const getCapabilityTrend = (table, column, limit = 100) =>
  httpGet(`${BASE}/capability/trend/${enc(table)}/${enc(column)}`, { limit });

/* ── I-MR 控制图 ────────────────────────────────────────────── */

/**
 * I-MR 控制图（含判异）。
 * 条件较长时用 POST 版本，避免 URL 超长被网关截断。
 */
export const getSpc = (table, column, { where = '', startTime = '', endTime = '', maxRows = 2000 } = {}) => {
  const query = new URLSearchParams();
  if (where) query.set('where', where);
  if (startTime) query.set('start_time', startTime);
  if (endTime) query.set('end_time', endTime);
  query.set('max_rows', String(maxRows));
  return httpGet(`${BASE}/spc/${enc(table)}/${enc(column)}?${query}`, undefined, { timeout: QUALITY_TIMEOUT });
};

/** POST 版控制图（条件长时用） */
export const computeSpc = (table, column, { where = '', startTime = '', endTime = '', maxRows = 2000 } = {}) =>
  httpPost(
    `${BASE}/spc/${enc(table)}/${enc(column)}`,
    { where, start_time: startTime, end_time: endTime, max_rows: maxRows },
    { timeout: QUALITY_TIMEOUT },
  );

/** 控制图历史快照 */
export const getSpcHistory = (table, column, limit = 100) =>
  httpGet(`${BASE}/spc/history/${enc(table)}/${enc(column)}`, { limit });

/* ── 总览与维护 ─────────────────────────────────────────────── */

/** 质量总览：规格覆盖 + 能力分布 + 快照量 */
export const getQualityOverview = () => httpGet(`${BASE}/overview`);

/** 清理老快照（默认 `dryRun: true`，只报告不删） */
export const purgeSnapshots = ({ days = 180, dryRun = true } = {}) =>
  httpPost(`${BASE}/snapshots/purge?days=${days}&dry_run=${dryRun ? 'true' : 'false'}`);
