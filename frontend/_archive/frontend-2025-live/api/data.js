/**
 * 结构化取数：只读执行 / 多段包 / 逐列画像 / 样本 / CSV 导出。
 *
 * 这一组是「别让模型猜数字」的底座 —— 页面上任何具体数值都应该从这里来，
 * 而不是让 LLM 在答案里写死一个它算出来的数。
 */
import { httpGet, httpPost } from './http';

const BASE = '/api/v1/data';
const enc = encodeURIComponent;

/** 执行长查询的超时（导出 / 画像可能扫全表） */
export const DATA_TIMEOUT = 120000;

/**
 * 数据库可用性（**不做实际连接**，可频繁轮询）。
 * `{available, driver, dsn_configured, reason, hint}`
 */
export const getDataHealth = () => httpGet(`${BASE}/health`);

/**
 * 执行单条只读 SELECT。
 * @returns {Promise<{columns:string[], rows:any[][], row_count:number, truncated:boolean, elapsed_ms:number}>}
 */
export const runQuery = ({ sql, maxRows = 200, title = '' }) =>
  httpPost(
    `${BASE}/query`,
    { sql, max_rows: maxRows, title },
    { timeout: DATA_TIMEOUT },
  );

/**
 * 多段取数：要么给生成器名 `tool` + `args`，要么直接给 `sqls[]`。
 * @returns {Promise<{items:Array<{title:string, ok:boolean, error?:string, ...}>, ok_count:number, failed_count:number}>}
 */
export const runBundle = ({ tool = '', args = {}, sqls = [], maxRows = 200, stopOnError = false }) =>
  httpPost(
    `${BASE}/bundle`,
    {
      tool,
      args,
      sqls: Array.from(sqls || []),
      max_rows: maxRows,
      stop_on_error: !!stopOnError,
    },
    { timeout: DATA_TIMEOUT },
  );

/**
 * 逐列画像：非空率 / 去重数 / 常量列 / 数值范围 / 取值样本。
 *
 * `constant_columns` 与 `all_null_columns` 必须显式看 —— 它们代表数据源根本
 * 没采集，而不是真实的 0。
 */
export const profileQuery = ({ sql, maxRows = 2000, topValues = 5 }) =>
  httpPost(`${BASE}/profile`, { sql, max_rows: maxRows, top_values: topValues }, { timeout: DATA_TIMEOUT });

/** 取样本行 + 列元信息 */
export const getSample = (table, { n = 20, orderBy = '' } = {}) =>
  httpGet(`${BASE}/sample/${enc(table)}`, { n, order_by: orderBy });

/**
 * 一条 SQL 导出一份 CSV（便捷入口；多份请用 `exports.js` 的批次接口）。
 * @returns {Promise<{batch:string, files:Array<{name:string, rows:number, bytes:number, sha256:string, download_url:string}>}>}
 */
export const exportCsv = ({ sql, tag = '', filename = '', maxRows = 20000 }) =>
  httpPost(
    `${BASE}/export`,
    { sql, tag, filename, max_rows: maxRows },
    { timeout: DATA_TIMEOUT },
  );
